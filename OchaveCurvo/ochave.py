import os
import math

from qgis.core import (
    QgsProject,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsVectorLayer,
    QgsField,
    QgsWkbTypes,
    QgsMarkerSymbol,
    QgsLineSymbol
)

from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox


# ─────────────────────────────────────────────
# CONFIGURACIÓN GENERAL
# ─────────────────────────────────────────────

RADIUS = 5.0
ARC_SEGMENTS = 48


# ─────────────────────────────────────────────
# CLASE PRINCIPAL DEL COMPLEMENTO
# ─────────────────────────────────────────────

class OchaveCurvoPlugin:

    def __init__(self, iface):
        self.iface = iface
        self.action = None

    def initGui(self):
        """
        Crea el botón en la barra de herramientas y el menú Vector.
        """

        icon_path = os.path.join(os.path.dirname(__file__), "icon.svg")
        icon = QIcon(icon_path)

        self.action = QAction(
            icon,
            "Crear Ochave Curvo R=5",
            self.iface.mainWindow()
        )

        self.action.setToolTip(
            "Crear ochave curvo con R=5 desde dos líneas seleccionadas"
        )

        self.action.triggered.connect(self.run)

        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToVectorMenu(
            "Ochave Curvo",
            self.action
        )

    def unload(self):
        """
        Elimina el botón y el menú cuando se desactiva el complemento.
        """

        self.iface.removeToolBarIcon(self.action)
        self.iface.removePluginVectorMenu(
            "Ochave Curvo",
            self.action
        )

    # ─────────────────────────────────────────
    # FUNCIONES BÁSICAS
    # ─────────────────────────────────────────

    def vertices_xy(self, geom):
        return [QgsPointXY(v.x(), v.y()) for v in geom.vertices()]

    def distance(self, p1, p2):
        return math.hypot(
            p2.x() - p1.x(),
            p2.y() - p1.y()
        )

    def normalize_vector(self, dx, dy):
        L = math.hypot(dx, dy)

        if L < 1e-12:
            return None

        return dx / L, dy / L

    def line_endpoints(self, geom):
        verts = self.vertices_xy(geom)

        if len(verts) < 2:
            raise ValueError("La línea no tiene suficientes vértices.")

        return verts[0], verts[-1]

    def next_layer_name(self, base_name):
        project = QgsProject.instance()

        existing_names = [
            lyr.name()
            for lyr in project.mapLayers().values()
        ]

        if base_name not in existing_names:
            return base_name

        i = 1

        while True:
            name = f"{base_name}_{i}"

            if name not in existing_names:
                return name

            i += 1

    def point_from_direction(self, origin, direction, length):
        dx, dy = direction

        return QgsPointXY(
            origin.x() + dx * length,
            origin.y() + dy * length
        )

    # ─────────────────────────────────────────
    # DETECCIÓN DEL VÉRTICE
    # ─────────────────────────────────────────

    def detect_vertex_by_nearest_endpoints(self, geom1, geom2):
        g1_start, g1_end = self.line_endpoints(geom1)
        g2_start, g2_end = self.line_endpoints(geom2)

        candidates = [
            (g1_start, g2_start),
            (g1_start, g2_end),
            (g1_end, g2_start),
            (g1_end, g2_end)
        ]

        best_pair = min(
            candidates,
            key=lambda pair: self.distance(pair[0], pair[1])
        )

        p1, p2 = best_pair

        vertex = QgsPointXY(
            (p1.x() + p2.x()) / 2.0,
            (p1.y() + p2.y()) / 2.0
        )

        return vertex

    def direction_from_vertex_to_opposite_endpoint(self, geom, vertex):
        p_start, p_end = self.line_endpoints(geom)

        d_start = self.distance(vertex, p_start)
        d_end = self.distance(vertex, p_end)

        if d_start <= d_end:
            target = p_end
        else:
            target = p_start

        dx = target.x() - vertex.x()
        dy = target.y() - vertex.y()

        direction = self.normalize_vector(dx, dy)

        if direction is None:
            raise ValueError("No se pudo calcular dirección desde el vértice.")

        return direction

    # ─────────────────────────────────────────
    # CÁLCULOS GEOMÉTRICOS
    # ─────────────────────────────────────────

    def angle_between_vectors(self, dir1, dir2):
        u1x, u1y = dir1
        u2x, u2y = dir2

        dot = u1x * u2x + u1y * u2y
        dot = max(-1.0, min(1.0, dot))

        theta = math.acos(dot)

        if theta <= 0:
            raise ValueError("El ángulo interior es cero o demasiado pequeño.")

        if abs(theta - math.pi) < 1e-9:
            raise ValueError(
                "Las líneas forman un ángulo de 180°. "
                "No se puede calcular un ochave curvo único."
            )

        return theta

    def calculate_ochave_values(self, theta, radius):
        half_theta = theta / 2.0

        t = radius / math.tan(half_theta)
        d = radius / math.sin(half_theta)

        return t, d

    def internal_bisector(self, dir1, dir2):
        u1x, u1y = dir1
        u2x, u2y = dir2

        bx = u1x + u2x
        by = u1y + u2y

        b = self.normalize_vector(bx, by)

        if b is None:
            raise ValueError(
                "Las dos líneas parecen estar en direcciones opuestas. "
                "No existe una bisectriz interna única."
            )

        return b

    # ─────────────────────────────────────────
    # CREAR CAPA DE BISECTRIZ
    # ─────────────────────────────────────────

    def create_bisector_layer(
        self,
        vertex,
        direction,
        d_value,
        theta_deg,
        t_value,
        radius,
        crs_id
    ):
        center_pt = self.point_from_direction(
            vertex,
            direction,
            d_value
        )

        layer_name = self.next_layer_name("Bisectriz")

        lyr = QgsVectorLayer(
            f"LineString?crs={crs_id}",
            layer_name,
            "memory"
        )

        pr = lyr.dataProvider()

        pr.addAttributes([
            QgsField("tipo", QVariant.String),
            QgsField("radio_R", QVariant.Double),
            QgsField("angulo_int", QVariant.Double),
            QgsField("t_tangente", QVariant.Double),
            QgsField("d_bisectriz", QVariant.Double),
            QgsField("azimut", QVariant.Double)
        ])

        lyr.updateFields()

        azimuth = math.degrees(
            math.atan2(
                center_pt.y() - vertex.y(),
                center_pt.x() - vertex.x()
            )
        )

        if azimuth < 0:
            azimuth += 360.0

        feat = QgsFeature()

        feat.setGeometry(
            QgsGeometry.fromPolylineXY([
                vertex,
                center_pt
            ])
        )

        feat.setAttributes([
            "bisectriz_centro_ochave",
            radius,
            theta_deg,
            t_value,
            d_value,
            azimuth
        ])

        pr.addFeature(feat)
        lyr.updateExtents()

        # ESTILO: bisectriz negra discontinua delgada
        sym = QgsLineSymbol.createSimple({
            "color": "0,0,0",
            "width": "0.25",
            "line_style": "dash"
        })

        lyr.renderer().setSymbol(sym)

        return lyr, azimuth, layer_name, center_pt

    # ─────────────────────────────────────────
    # CREAR CAPA DE PUNTOS
    # ─────────────────────────────────────────

    def create_ochave_points_layer(
        self,
        tangent_pt_1,
        tangent_pt_2,
        center_pt,
        theta_deg,
        t_value,
        d_value,
        radius,
        crs_id
    ):
        layer_name = self.next_layer_name("Puntos_Ochave")

        lyr = QgsVectorLayer(
            f"Point?crs={crs_id}",
            layer_name,
            "memory"
        )

        pr = lyr.dataProvider()

        pr.addAttributes([
            QgsField("tipo", QVariant.String),
            QgsField("radio_R", QVariant.Double),
            QgsField("angulo_int", QVariant.Double),
            QgsField("distancia", QVariant.Double),
            QgsField("descripcion", QVariant.String)
        ])

        lyr.updateFields()

        points_data = [
            (
                tangent_pt_1,
                "tangente_1",
                t_value,
                "Punto de tangencia sobre el primer segmento"
            ),
            (
                tangent_pt_2,
                "tangente_2",
                t_value,
                "Punto de tangencia sobre el segundo segmento"
            ),
            (
                center_pt,
                "centro_arco",
                d_value,
                "Centro del arco ubicado sobre la bisectriz"
            )
        ]

        for pt, tipo, distancia, descripcion in points_data:
            feat = QgsFeature()

            feat.setGeometry(
                QgsGeometry.fromPointXY(pt)
            )

            feat.setAttributes([
                tipo,
                radius,
                theta_deg,
                distancia,
                descripcion
            ])

            pr.addFeature(feat)

        lyr.updateExtents()

        # ESTILO: puntos tipo X negra
        sym = QgsMarkerSymbol.createSimple({
            "name": "cross2",
            "color": "0,0,0",
            "outline_color": "0,0,0",
            "size": "3.0",
            "outline_width": "0.35"
        })

        lyr.renderer().setSymbol(sym)

        return lyr, layer_name

    # ─────────────────────────────────────────
    # CREAR ARCO DEL OCHAVE
    # ─────────────────────────────────────────

    def shortest_angle_delta(self, a1, a2):
        delta = a2 - a1

        while delta > math.pi:
            delta -= 2.0 * math.pi

        while delta < -math.pi:
            delta += 2.0 * math.pi

        return delta

    def create_arc_points(
        self,
        center_pt,
        tangent_pt_1,
        tangent_pt_2,
        radius,
        segments
    ):
        a1 = math.atan2(
            tangent_pt_1.y() - center_pt.y(),
            tangent_pt_1.x() - center_pt.x()
        )

        a2 = math.atan2(
            tangent_pt_2.y() - center_pt.y(),
            tangent_pt_2.x() - center_pt.x()
        )

        delta = self.shortest_angle_delta(a1, a2)

        arc_points = []

        for i in range(segments + 1):
            factor = i / float(segments)
            angle = a1 + delta * factor

            pt = QgsPointXY(
                center_pt.x() + radius * math.cos(angle),
                center_pt.y() + radius * math.sin(angle)
            )

            arc_points.append(pt)

        return arc_points

    def create_ochave_arc_layer(
        self,
        center_pt,
        tangent_pt_1,
        tangent_pt_2,
        theta_deg,
        radius,
        crs_id
    ):
        layer_name = self.next_layer_name("Ochave")

        lyr = QgsVectorLayer(
            f"LineString?crs={crs_id}",
            layer_name,
            "memory"
        )

        pr = lyr.dataProvider()

        pr.addAttributes([
            QgsField("tipo", QVariant.String),
            QgsField("radio_R", QVariant.Double),
            QgsField("angulo_int", QVariant.Double),
            QgsField("segmentos", QVariant.Int),
            QgsField("descripcion", QVariant.String)
        ])

        lyr.updateFields()

        arc_points = self.create_arc_points(
            center_pt,
            tangent_pt_1,
            tangent_pt_2,
            radius,
            ARC_SEGMENTS
        )

        feat = QgsFeature()

        feat.setGeometry(
            QgsGeometry.fromPolylineXY(arc_points)
        )

        feat.setAttributes([
            "ochave_curvo",
            radius,
            theta_deg,
            ARC_SEGMENTS,
            "Arco circular entre los puntos de tangencia con centro en centro_arco"
        ])

        pr.addFeature(feat)
        lyr.updateExtents()

        # ESTILO: ochave negro continuo grueso
        sym = QgsLineSymbol.createSimple({
            "color": "0,0,0",
            "width": "0.80",
            "line_style": "solid"
        })

        lyr.renderer().setSymbol(sym)

        return lyr, layer_name

    # ─────────────────────────────────────────
    # EJECUTAR BOTÓN
    # ─────────────────────────────────────────

    def run(self):
        layer = self.iface.activeLayer()

        if layer is None:
            QMessageBox.warning(
                None,
                "Ochave curvo",
                "No hay capa activa."
            )
            return

        if layer.geometryType() != QgsWkbTypes.LineGeometry:
            QMessageBox.warning(
                None,
                "Ochave curvo",
                "La capa activa debe ser una capa de líneas."
            )
            return

        selected = layer.selectedFeatures()

        if len(selected) != 2:
            QMessageBox.warning(
                None,
                "Ochave curvo",
                f"Selecciona exactamente 2 líneas.\nSeleccionadas: {len(selected)}"
            )
            return

        geom1 = selected[0].geometry()
        geom2 = selected[1].geometry()

        crs_id = layer.crs().authid()

        try:
            vertex = self.detect_vertex_by_nearest_endpoints(
                geom1,
                geom2
            )

            dir1 = self.direction_from_vertex_to_opposite_endpoint(
                geom1,
                vertex
            )

            dir2 = self.direction_from_vertex_to_opposite_endpoint(
                geom2,
                vertex
            )

            theta = self.angle_between_vectors(
                dir1,
                dir2
            )

            theta_deg = math.degrees(theta)

            t_value, d_value = self.calculate_ochave_values(
                theta,
                RADIUS
            )

            bis_dir = self.internal_bisector(
                dir1,
                dir2
            )

            tangent_pt_1 = self.point_from_direction(
                vertex,
                dir1,
                t_value
            )

            tangent_pt_2 = self.point_from_direction(
                vertex,
                dir2,
                t_value
            )

        except Exception as e:
            QMessageBox.critical(
                None,
                "Ochave curvo",
                f"Error calculando geometría:\n{e}"
            )
            return

        bis_layer, azimuth, bis_layer_name, center_pt = self.create_bisector_layer(
            vertex,
            bis_dir,
            d_value,
            theta_deg,
            t_value,
            RADIUS,
            crs_id
        )

        points_layer, points_layer_name = self.create_ochave_points_layer(
            tangent_pt_1,
            tangent_pt_2,
            center_pt,
            theta_deg,
            t_value,
            d_value,
            RADIUS,
            crs_id
        )

        ochave_layer, ochave_layer_name = self.create_ochave_arc_layer(
            center_pt,
            tangent_pt_1,
            tangent_pt_2,
            theta_deg,
            RADIUS,
            crs_id
        )

        QgsProject.instance().addMapLayer(bis_layer)
        QgsProject.instance().addMapLayer(points_layer)
        QgsProject.instance().addMapLayer(ochave_layer)

        self.iface.messageBar().pushSuccess(
            "Ochave curvo",
            f"✔ {bis_layer_name}, {points_layer_name} y {ochave_layer_name} generadas | "
            f"R={RADIUS:.2f} | θ={theta_deg:.3f}° | "
            f"t={t_value:.3f} | d={d_value:.3f}"
        )